"""Build the final evaluation report (P53).

    python -m scripts.build_final_report            # writes docs/evaluation_report_final.md
    python -m scripts.build_final_report --check    # exit 1 if the committed report is out of date

Everything is read from the runner's ``results/challenge_N.metrics.json`` files, the state files and
the traces (``scripts.final_report_data``); the prose around the tables states only what those files
show. A metric with no value is listed with the reason the runner gave, never filled in.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path
from typing import Annotated

import typer
import yaml

from ara.config import project_root
from evaluation.run_models import EvaluationReport, MetricOutcome, OutcomeStatus
from scripts.final_report_data import FinalData, load_final_data

__all__ = ["app", "build", "main", "render"]

app = typer.Typer(add_completion=False, help=__doc__)
DOC = Path("docs") / "evaluation_report_final.md"
DIMENSIONS = ("accuracy", "completeness", "insight", "architecture")


def _num(value: float | None) -> str:
    if value is None:
        return "n/a"
    return f"{value:,.0f}" if abs(value) >= 1000 else f"{value:.3g}"


def _outcomes(report: EvaluationReport) -> dict[str, MetricOutcome]:
    return {o.result.metric_id.value: o for o in report.outcomes}


def _cell(outcome: MetricOutcome | None) -> str:
    if outcome is None:
        return "-"
    result = outcome.result
    if result.value is None:
        return "pending" if outcome.status is OutcomeStatus.PENDING else "n/a"
    mark = {True: " ✓", False: " ✗", None: ""}[result.met_target]
    return f"{_num(result.value)}{mark}"


def _short(text: str | None, limit: int = 150) -> str:
    one = re.sub(r"\s+", " ", text or "").replace("|", "/")
    return one if len(one) <= limit else one[: limit - 1] + "…"


def _runs(d: FinalData) -> list[str]:
    rows = [
        "| challenge | title | mode | recorded | session | claims | evidence | tool calls | file |"
    ]
    rows.append("|---|---|---|---|---|---|---|---|---|")
    items = [(str(n), e) for n, e in d.official.items()]
    if d.seeded is not None:
        items.append(("7 (seeded)", d.seeded))
    for label, entry in items:
        r = entry.report
        title = r.score.title if r.score else "-"
        rows.append(
            f"| {label} | {title} | {r.run.mode} | {r.generated_at:%Y-%m-%d} | `{r.run.session_id}` | "
            f"{r.run.claims} | {r.run.evidence} | {r.run.tool_calls} | `{entry.source}` |"
        )
    return rows


def _matrix(d: FinalData) -> list[str]:
    cols = list(d.official)
    head = "| metric | name | target | " + " | ".join(f"C{n}" for n in cols)
    seeded = d.seeded is not None
    rows = [head + (" | C7 seeded |" if seeded else " |")]
    rows.append("|---|---|---|" + "---|" * (len(cols) + (1 if seeded else 0)))
    for spec in d.specs.metrics:
        key = spec.id.value
        cells = [_cell(_outcomes(d.report(n)).get(key)) for n in cols]
        if d.seeded is not None:
            cells.append(_cell(_outcomes(d.seeded.report).get(key)))
        rows.append(
            f"| {key} | {spec.name} | {_short(spec.target.text, 60)} | " + " | ".join(cells) + " |"
        )
    return rows


def _targets(d: FinalData) -> list[str]:
    rows = [
        "| metric | unit | evaluated | target met | not met | measured, no threshold | not evaluated |",
        "|---|---|---|---|---|---|---|",
    ]
    for spec in d.specs.metrics:
        key = spec.id.value
        met, unmet, info, none = [], [], [], []
        for n in d.official:
            o = _outcomes(d.report(n)).get(key)
            if o is None or o.result.value is None:
                none.append(n)
            elif o.result.met_target is True:
                met.append(n)
            elif o.result.met_target is False:
                unmet.append(n)
            else:
                info.append(n)

        def names(ns: list[int]) -> str:
            return ", ".join(f"C{n}" for n in ns) or "-"

        rows.append(
            f"| {key} | {spec.unit} | {len(met) + len(unmet) + len(info)} of {len(d.official)} | "
            f"{len(met)} ({names(met)}) | {len(unmet)} ({names(unmet)}) | {len(info)} ({names(info)}) | "
            f"{len(none)} ({names(none)}) |"
        )
    return rows


def _scores(d: FinalData) -> list[str]:
    rows = ["| challenge | " + " | ".join(DIMENSIONS) + " | points | quality (RQB) | provisional |"]
    rows.append("|---|---|---|---|---|---|---|---|")
    total = maximum = 0.0
    for n in d.official:
        s = d.report(n).score
        if s is None:
            continue
        cells = [
            f"{x.points:.1f}/{x.max_points}" if x.points is not None else f"n/a/{x.max_points}"
            for x in (s.dimension(name) for name in DIMENSIONS)
        ]
        total += s.points or 0.0
        maximum += s.max_points
        rows.append(
            f"| C{n} {s.title} | " + " | ".join(cells) + f" | {_num(s.points)}/{s.max_points} | "
            f"{_num(s.quality)} | {'yes' if s.quality_provisional else 'no'} |"
        )
    rows.append(f"| **sum** | | | | | {total:.1f}/{maximum:.0f} | | |")
    return rows


def _mapping(d: FinalData) -> list[str]:
    rows = ["| dimension | metrics feeding it | panel (weight) |", "|---|---|---|"]
    raw = yaml.safe_load((d.root / "evaluation" / "scoring.yaml").read_text(encoding="utf-8"))
    for name in DIMENSIONS:
        ids = [m for m, dim in raw["metric_dimension"].items() if dim == name]
        panel = [f"{p} ({v['weight']})" for p, v in raw["rqb"].items() if name in v["dimensions"]]
        rows.append(f"| {name} | {', '.join(ids)} | {', '.join(panel)} |")
    return rows


def _badges(d: FinalData) -> list[str]:
    rows = [
        "| badge | status | evidence (the runner's reason) | with the seeded Challenge 7 run |",
        "|---|---|---|---|",
    ]
    seeded = {b.badge: b for b in d.badges_seeded}
    for b in d.badges:
        s = seeded[b.badge]
        also = (
            "same"
            if (s.status, s.reason) == (b.status, b.reason)
            else f"{s.status.value}: {_short(s.reason, 120)}"
        )
        rows.append(f"| {b.title} | {b.status.value} | {_short(b.reason, 200)} | {also} |")
    return rows


def _tool_evidence(d: FinalData) -> list[str]:
    rows = ["| tool | challenges with a call that returned data |", "|---|---|"]
    for tool in d.config.tools:
        have = [f"C{n}" for n, used in d.tools.items() if tool in used]
        rows.append(f"| {tool} | {', '.join(have) or 'none recorded as an executor tool call'} |")
    return rows


def _gaps(d: FinalData) -> list[str]:
    rows = ["| challenge | metric | reason the runner gave |", "|---|---|---|"]
    for n in d.official:
        for o in d.report(n).outcomes:
            if o.result.value is None:
                rows.append(
                    f"| C{n} | {o.result.metric_id.value} | {_short(o.result.reason_if_none, 170)} |"
                )
    return rows


def _judge(d: FinalData) -> list[str]:
    models: Counter[str] = Counter()
    failed = 0
    for n in d.official:
        for o in d.report(n).outcomes:
            if o.result.judge_model:
                models[o.result.judge_model] += 1
            if o.result.value is None and "judge samples were valid" in (
                o.result.reason_if_none or ""
            ):
                failed += 1
    listed = ", ".join(f"`{m}` ({c})" for m, c in models.most_common()) or "none"
    return [
        f"Judge models that produced a value, with the number of metric results each produced: {listed}.",
        (
            f"{failed} judged metric results have no value because fewer than the two required of three samples were valid "
            "(free-tier rate limits); they are listed in section 8 and are not estimated."
            if failed
            else "Every judged metric has a value in the committed evaluations."
        ),
        "Challenges 3, 5 and 8 were first scored while the judge providers were rate-limited and had no value for AD-1, CS-1 and "
        "CS-3; they were scored again on 2026-10-23 (judge route led by `gemini-3.1-flash-lite`) on the same run folders, and the "
        "committed files are the second scoring. That also lowered their matrix points, because the filled metrics join the "
        "dimension means. The second scoring moved Challenge 3's AB-3 from 3 to 4 with the run unchanged, which is the size of "
        "the judge's sampling variance on a 1-5 rubric.",
        "A judged metric uses the median of the valid samples. The judge route is built from a different model family than the "
        "generator's default to limit self-preference bias (R8), but the router can fall back to the generator's provider when quota "
        "runs out, and the metric result records the judge models used, not whether they matched the generator. A rubric score is a "
        "lean, not a measurement (`docs/evaluation.md`); a sample split (for example 5, 2, 5, 5) is reported as the median with the "
        "dissent noted in the challenge write-up.",
    ]


def _benchmark(d: FinalData) -> list[str]:
    rows = [
        "| challenge | gold status | BM-1 | BM-2 | BM-3 | BM-4 | BM-5 |",
        "|---|---|---|---|---|---|---|",
    ]
    for n in d.official:
        b = d.report(n).benchmark
        if b is None:
            rows.append(f"| C{n} | NOT AVAILABLE | - | - | - | - | - |")
            continue
        by = {r.metric: r for r in b.results}
        cells = [
            _num(by[k].value) if k in by and by[k].value is not None else "n/a"
            for k in ("BM-1", "BM-2", "BM-3", "BM-4", "BM-5")
        ]
        who = f" ({b.ticker})" if b.ticker else ""
        rows.append(f"| C{n} | {b.gold_status}{who} | " + " | ".join(cells) + " |")
    return rows


def _attribution(d: FinalData) -> list[str]:
    rows = [
        "| challenge | cited evidence | top tools by share of cited evidence |",
        "|---|---|---|",
    ]
    for n in d.official:
        a = d.report(n).attribution
        if a is None:
            rows.append(f"| C{n} | - | not computed |")
            continue
        top = sorted(a.tools, key=lambda t: -(t.share_of_cited or 0.0))[:3]
        text = ", ".join(f"{t.tool} {(t.share_of_cited or 0.0):.0%}" for t in top)
        rows.append(f"| C{n} | {a.cited_evidence} | {text} |")
    return rows


def _findings(d: FinalData) -> list[str]:
    always, never = [], []
    for spec in d.specs.metrics:
        verdicts = [
            o.result.met_target
            for n in d.official
            if (o := _outcomes(d.report(n)).get(spec.id.value)) and o.result.value is not None
        ]
        if verdicts and all(v is True for v in verdicts):
            always.append(spec.id.value)
        if verdicts and all(v is False for v in verdicts):
            never.append(spec.id.value)
    dims: dict[str, list[float]] = {name: [] for name in DIMENSIONS}
    for n in d.official:
        s = d.report(n).score
        if s is not None:
            for name in DIMENSIONS:
                att = s.dimension(name).attainment
                if att is not None:
                    dims[name].append(att)
    mean = {name: sum(v) / len(v) for name, v in dims.items() if v}
    best, worst = max(mean, key=lambda k: mean[k]), min(mean, key=lambda k: mean[k])
    return [
        f"- **Met in every challenge where it was evaluated:** {', '.join(always) or 'none'}.",
        f"- **Not met in any challenge where it was evaluated:** {', '.join(never) or 'none'}.",
        "- **Dimension attainment** (mean of the eight challenges): "
        + ", ".join(f"{k} {v:.2f}" for k, v in mean.items())
        + f". Strongest: {best}; weakest: {worst}.",
    ]


def _debt(d: FinalData) -> list[str]:
    rows = []
    for line in (d.root / "docs" / "TECHNICAL_DEBT.md").read_text(encoding="utf-8").splitlines():
        cells = [c.strip() for c in line.split("|")]
        if (
            len(cells) > 5
            and cells[1].startswith("TD-")
            and re.fullmatch(r"P(4[2-9]|5[0-2])", cells[4])
        ):
            status = cells[6] if len(cells) > 6 else ""
            rows.append(f"| {cells[1]} | {cells[4]} | {status or '-'} | {_short(cells[3], 260)} |")
    return ["| id | opened | status | what |", "|---|---|---|---|", *sorted(rows)]


def _seeds(d: FinalData) -> list[str]:
    seeds = []
    trace = d.root / "results" / "traces" / "challenge_8.trace.jsonl"
    for line in trace.read_text(encoding="utf-8").splitlines():
        span = json.loads(line)
        if span["kind"] == "injected_fault" and "seed" in span["attrs"]:
            seeds.append(str(span["attrs"]["seed"]))
    return sorted(set(seeds))


def render(d: FinalData) -> str:
    """The report text."""
    seeds = ", ".join(_seeds(d)) or "none recorded"
    out = [
        "# Evaluation report (final)",
        "",
        "ARA-1, ZeTheta Project 1A. Generated by `python -m scripts.build_final_report` from the eight challenges' "
        "`results/challenge_N.metrics.json` files (the newest evaluation of each, as the dashboard picks them), their state files "
        "and traces. Every number below is a value in one of those files; the file is named in the run table. "
        "`results/evaluation_report.md` holds the per-challenge strengths and weaknesses, `results/dashboard.md` the same matrix, "
        "and `results/evaluation_report_v2.md` the before and after of the P51 optimization pass.",
        "",
        "## 1. Runs evaluated",
        "",
        *_runs(d),
        "",
        "All runs are live (real providers, free tiers). They are single runs: no repeat was made, so run-to-run variance is not "
        "estimated, and a plan written by the model differs between runs (`docs/optimization_log.md`).",
        "",
        "## 2. All 22 metrics for all 8 challenges",
        "",
        "✓ target met, ✗ target not met, no mark = measured but the source gives no threshold, `n/a` = the runner could not compute it "
        "(reasons in section 8), `pending` = judged metric awaiting a judge. Units are in the specification table "
        "(`evaluation/metric_specs.yaml`, section 3).",
        "",
        *_matrix(d),
        "",
        "## 3. Targets against actuals, per metric",
        "",
        *_targets(d),
        "",
        "## 4. Scores",
        "",
        "Points are the source's 700-point matrix (ledger B-11..B-13: the printed totals are re-added by the loader): each metric "
        "feeds exactly one dimension and a dimension's points are its maximum times the mean attainment of the metrics that could be "
        "computed. The metric to dimension mapping is ours, because the source does not give one (TD-201); it is data in "
        "`evaluation/scoring.yaml`. Research quality is the Research Quality Board's weighted mean (accuracy 40, insight and "
        "completeness 35, architecture 25). A score is **provisional** when a metric in it could not be computed, and a provisional "
        "score is never used to award a badge.",
        "",
        *_mapping(d),
        "",
        *_scores(d),
        "",
        "The sum is over the eight challenges' maxima (700 in the source). It is a sum of provisional scores and says how far the "
        "runs are from the maximum under this mapping, not how a grader would mark them.",
        "",
        "## 5. Badges",
        "",
        "Zero Hallucination rests on FA-5, which counts claims in the final report with no evidence id, calculation id or trace "
        "provenance in the run; the verifier removes such claims before the report is written, so it counts what survived. "
        "Evaluated across the eight challenges with `evaluation.badges.evaluate_badges` (the per-challenge `metrics.json` files "
        "cannot hold a cross-challenge badge, so theirs are empty). The Memory Master rule reads Challenge 7: the table shows the "
        "unseeded run, and the last column what changes with the seeded run.",
        "",
        *_badges(d),
        "",
        "Tools that returned data, from the executor's `tool_call` spans. Four tools are used by the pipeline rather than chosen by "
        "the agent (calculation by the synthesis stage, the report generator by the reporter, memory writes by the memory writer, "
        "claim checking by the verifier); they leave no executor span, so the Full Stack rule as defined in "
        "`evaluation/scoring.yaml` cannot count them.",
        "",
        *_tool_evidence(d),
        "",
        "## 6. Strengths and weaknesses",
        "",
        *_findings(d),
        "",
        "Per-challenge lists of metrics met, not met and not computed are in `results/evaluation_report.md`.",
        "",
        "## 7. Attribution: where the cited evidence comes from",
        "",
        *_attribution(d),
        "",
        "## 8. Metrics with no value",
        "",
        *_gaps(d),
        "",
        "## 9. Limits of the judge and the gold benchmark",
        "",
        *_judge(d),
        "",
        "Gold summaries are authored for three companies only (AAPL, MSFT, TSLA). A challenge whose companies have none shows "
        "`NO_GOLD` and no benchmark value; nothing is substituted.",
        "",
        *_benchmark(d),
        "",
        "## 10. Known failures",
        "",
        "Technical-debt items opened by the challenge, stress, trace and optimization prompts (P42 to P52), from `docs/TECHNICAL_DEBT.md`.",
        "",
        *_debt(d),
        "",
        "## 11. Reproducing a result",
        "",
        "```",
        "python -m scripts.run_challenge --challenge N --live                  # one challenge; needs the keys in .env",
        "python -m scripts.evaluate_run results/_cNrunK --challenge N          # writes metrics.json and metrics.md",
        "python -m scripts.evaluate_run results/_cNrunK --challenge N --judge --benchmark   # adds the judged metrics and the gold comparison",
        "python -m scripts.build_dashboard                                     # dashboard and per-challenge report",
        "python -m scripts.build_final_report                                  # this document",
        "```",
        "",
        f"Seeds: the failure injector's seed for Challenge 8 is {seeds} (recorded on its `injected_fault` spans); the other seven "
        "challenges use no random input. The model that wrote each run is not recorded in `metrics.json`; the routes in "
        "`config/models.yaml` at the time were Gemini `gemini-3.5-flash-lite` first for classification, extraction and reasoning, with "
        "Groq `openai/gpt-oss-20b` and `qwen/qwen3.8-27b` as fallbacks and the judge (the route now leads with "
        "`gemini-3.1-flash-lite`, changed 2026-10-23 after the 3.5 quota ran out). Run dates are in section 1. The live runs "
        "depended on provider data that has since moved, so a rerun will differ; the offline replay "
        "(`ara research ... --offline-replay`) is the deterministic way to see the system work.",
        "",
    ]
    return "\n".join(out)


def build(root: Path | None = None) -> str:
    """The report text for the repository at ``root``."""
    return render(load_final_data(root))


@app.command()
def main(
    check: Annotated[
        bool, typer.Option(help="Exit 1 if the committed report is out of date.")
    ] = False,
) -> None:
    """Write the report."""
    root = project_root()
    text = build(root)
    if check:
        current = (root / DOC).read_text(encoding="utf-8") if (root / DOC).exists() else ""
        if current != text:
            typer.echo(
                "FAIL docs/evaluation_report_final.md is out of date: run python -m scripts.build_final_report"
            )
            raise typer.Exit(1)
        typer.echo("final evaluation report is current")
        return
    (root / DOC).write_text(text, encoding="utf-8")
    typer.echo(f"wrote {DOC} ({len(text.split())} words)")


if __name__ == "__main__":
    app()
