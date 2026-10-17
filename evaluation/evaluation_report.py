"""``results/evaluation_report.md``: strengths and weaknesses read from the evaluations (P41).

Every sentence is generated from an evaluation's data: a strength is a metric whose target was
met, a weakness one whose target was not, a gap one with no value and the reason it gave. No
finding is written by hand and none is invented; a challenge with no evaluation does not appear.
"""

from __future__ import annotations

from evaluation.dashboard import DashboardEntry, latest_per_challenge
from evaluation.render_extra import cell
from evaluation.run_models import MetricOutcome, OutcomeStatus

__all__ = ["render_evaluation_report"]


def _line(outcome: MetricOutcome) -> str:
    result = outcome.result
    value = "-" if result.value is None else f"{result.value:.4g} {result.unit}"
    return f"- **{result.metric_id.value}** {outcome.name}: {value} (target {result.target or '-'})"


def _challenge(entry: DashboardEntry) -> list[str]:
    report = entry.report
    outcomes = report.outcomes
    met = [
        o for o in outcomes if o.status is OutcomeStatus.COMPUTED and o.result.met_target is True
    ]
    unmet = [
        o for o in outcomes if o.status is OutcomeStatus.COMPUTED and o.result.met_target is False
    ]
    info = [
        o for o in outcomes if o.status is OutcomeStatus.COMPUTED and o.result.met_target is None
    ]
    gaps = [o for o in outcomes if o.status is not OutcomeStatus.COMPUTED]
    title = f"Challenge {entry.challenge}" if entry.challenge is not None else "Unnumbered run"
    lines = [
        f"## {title} (version {entry.version})",
        "",
        f"Mode: **{report.run.mode or 'unknown'}**; session `{report.run.session_id}`; "
        f"{report.run.claims} claims, {report.run.evidence} evidence records, "
        f"{report.run.tool_calls} tool calls.",
    ]
    score = report.score
    if score is not None:
        points = f"{score.points:g} of {score.max_points}" if score.points is not None else "none"
        quality = f"{score.quality:.3f}" if score.quality is not None else "none"
        lines.append(
            f"Matrix points {points}; research quality {quality}"
            + ("" if score.complete else "; **provisional** (a metric is missing).")
        )
    lines += ["", f"### Strengths - {len(met)} targets met", ""]
    lines += [_line(o) for o in met] or ["- none"]
    lines += ["", f"### Weaknesses - {len(unmet)} targets not met", ""]
    lines += [_line(o) for o in unmet] or ["- none"]
    if info:
        lines += ["", "### Measured without a threshold", ""] + [_line(o) for o in info]
    if gaps:
        lines += ["", f"### Not computed - {len(gaps)}", ""]
        lines += [
            f"- **{o.result.metric_id.value}** {o.name}: {cell(o.result.reason_if_none, 220)}"
            for o in gaps
        ]
    judged = [o for o in outcomes if o.judge is not None]
    if judged:
        models = sorted({m for o in judged if o.judge for m in o.judge.models})
        flagged = [o.name for o in judged if o.judge and o.judge.injection_flags]
        lines += [
            "",
            "### Judge",
            "",
            f"{len(judged)} judged results from {', '.join(models) or 'no model'}"
            + (f"; instruction-like text found for {', '.join(flagged)}." if flagged else "."),
        ]
    bench = report.benchmark
    if bench is not None:
        lines += [
            "",
            "### Benchmark",
            "",
            f"Gold summary for {bench.ticker or 'the company'}: **{bench.gold_status}**.",
        ]
        lines += [
            f"- **{r.metric}** {r.name}: "
            + (f"{r.value:g} {r.unit}" if r.value is not None else cell(r.reason_if_none, 160))
            for r in bench.results
        ]
    attr = report.attribution
    if attr is not None and attr.tools:
        top = attr.tools[0]
        lines += [
            "",
            "### Attribution",
            "",
            f"Most cited evidence comes from `{top.tool}` ({top.cited} of {attr.cited_evidence} "
            f"cited records); {attr.claims} verified claims in all.",
        ]
    return [*lines, ""]


def render_evaluation_report(entries: list[DashboardEntry]) -> str:
    """Return the evaluation report for the latest version of each challenge."""
    lines = ["# Evaluation report", ""]
    if not entries:
        return "\n".join([*lines, "No evaluated run was found.", ""])
    latest = latest_per_challenge(entries)
    replayed = [e for e in latest.values() if e.report.run.mode == "offline_replay"]
    lines += [
        f"{len(latest)} challenge evaluation(s), generated from their `metrics.json` files; every "
        "finding below is read from that data.",
    ]
    if replayed:
        lines.append(
            f"**{len(replayed)} of them are offline replays of recorded data**: they measure the "
            "pipeline on that data, not a live system."
        )
    lines.append("")
    for entry in latest.values():
        lines += _challenge(entry)
    unmet_by_metric: dict[str, int] = {}
    for entry in latest.values():
        for o in entry.report.outcomes:
            if o.status is OutcomeStatus.COMPUTED and o.result.met_target is False:
                unmet_by_metric[o.result.metric_id.value] = (
                    unmet_by_metric.get(o.result.metric_id.value, 0) + 1
                )
    if len(latest) > 1 and unmet_by_metric:
        lines += ["## Across challenges", ""]
        lines += [
            f"- {metric}: target not met in {n} of {len(latest)} challenges"
            for metric, n in sorted(unmet_by_metric.items(), key=lambda kv: (-kv[1], kv[0]))
        ]
        lines.append("")
    return "\n".join(lines)
