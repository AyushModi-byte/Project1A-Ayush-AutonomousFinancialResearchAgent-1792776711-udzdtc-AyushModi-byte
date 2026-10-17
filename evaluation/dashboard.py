"""The dashboard: challenges x metrics x versions (P41; PRD §61).

Input is the ``metrics.json`` files evaluations wrote
(:class:`~evaluation.run_models.EvaluationReport`).
Each is one *entry*: a version label, a challenge, and its report. Output is a markdown and a
self-contained HTML page with

* the **matrix** of the latest version of each challenge: one cell per metric, as value and state
  (met, not met, no threshold, not available, pending);
* the **versions** table: matrix points, research quality and metrics computed per challenge and
  version, so a before/after of an optimisation is visible;
* the **benchmark** state per entry (NOT AUTHORED / no gold / compared).

Nothing is computed here beyond layout: every number is read from an evaluation, and a metric an
evaluation did not compute is shown as such, never as a zero.
"""

from __future__ import annotations

import html
import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from ara.errors import EvaluationError
from evaluation.render_extra import cell
from evaluation.run_models import EvaluationReport, MetricOutcome, OutcomeStatus

__all__ = [
    "DashboardEntry",
    "collect",
    "latest_per_challenge",
    "load_entry",
    "render_html",
    "render_markdown",
    "write_dashboard",
]

_FILE: Final = re.compile(r"^challenge_(\d+)(?:_(run\d+))?\.metrics\.json$")


@dataclass(frozen=True, slots=True)
class DashboardEntry:
    """One evaluation: a version label, and the report."""

    version: str
    report: EvaluationReport
    source: str

    @property
    def challenge(self) -> int | None:
        """The challenge number the evaluation scored, if any."""
        return self.report.challenge


def load_entry(path: Path, version: str) -> DashboardEntry:
    """Read one ``metrics.json``.

    Raises:
        ara.errors.EvaluationError: The file is unreadable or is not an evaluation.
    """
    try:
        report = EvaluationReport.model_validate_json(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise EvaluationError(f"{path.name} is not an evaluation report: {str(exc)[:200]}") from exc
    return DashboardEntry(version, report, path.name)


def collect(results_dir: Path, extra: Iterable[tuple[str, Path]] = ()) -> list[DashboardEntry]:
    """Load ``challenge_N[_runK].metrics.json`` from ``results_dir`` plus ``(label, path)`` pairs.

    ``challenge_N.metrics.json`` is version ``final``; ``challenge_N_run1`` is ``run1``.
    """
    entries: list[DashboardEntry] = []
    for path in sorted(results_dir.glob("challenge_*.metrics.json")):
        match = _FILE.match(path.name)
        if match:
            entries.append(load_entry(path, match.group(2) or "final"))
    entries += [load_entry(path, label) for label, path in extra]
    return entries


def _version_key(version: str) -> tuple[int, int, str]:
    if version == "final":
        return (2, 0, version)
    match = re.fullmatch(r"run(\d+)", version)
    return (1, int(match.group(1)), version) if match else (0, 0, version)


def latest_per_challenge(entries: Iterable[DashboardEntry]) -> dict[int | None, DashboardEntry]:
    """Return the newest version of each challenge (``final`` > highest ``runN`` > others)."""
    best: dict[int | None, DashboardEntry] = {}
    for entry in entries:
        current = best.get(entry.challenge)
        if current is None or _version_key(entry.version) >= _version_key(current.version):
            best[entry.challenge] = entry
    return dict(sorted(best.items(), key=lambda kv: (kv[0] is None, kv[0] or 0)))


def _state(outcome: MetricOutcome) -> str:
    if outcome.status is OutcomeStatus.PENDING:
        return "pending"
    if outcome.result.value is None:
        return "na"
    return {True: "met", False: "unmet", None: "info"}[outcome.result.met_target]


def _short(outcome: MetricOutcome) -> str:
    value = outcome.result.value
    if value is None:
        return "pending" if outcome.status is OutcomeStatus.PENDING else "n/a"
    return f"{value:.3g}"


def _metric_ids(entries: Iterable[DashboardEntry]) -> list[str]:
    seen: dict[str, None] = {}
    for entry in entries:
        for outcome in entry.report.outcomes:
            seen.setdefault(outcome.result.metric_id.value, None)
    return list(seen)


def _points(report: EvaluationReport) -> tuple[str, str, str]:
    score = report.score
    if score is None:
        return "-", "-", "-"
    points = "-" if score.points is None else f"{score.points:g}/{score.max_points}"
    quality = "-" if score.quality is None else f"{score.quality:.3f}"
    return points, quality, "yes" if score.complete else "provisional"


def _title(entry: DashboardEntry) -> str:
    return f"Challenge {entry.challenge}" if entry.challenge is not None else "No challenge"


def _bench_state(entry: DashboardEntry) -> str:
    bench = entry.report.benchmark
    if bench is None:
        return "not run"
    values = [r for r in bench.results if r.value is not None]
    return f"{bench.gold_status}: {len(values)} of {len(bench.results)} computed"


def render_markdown(entries: list[DashboardEntry]) -> str:
    """Return the dashboard as markdown."""
    if not entries:
        return (
            "# Evaluation dashboard\n\nNo evaluated run was found. Evaluate a run with "
            "`python -m scripts.evaluate_run <run-dir> --challenge N` and rebuild.\n"
        )
    latest = latest_per_challenge(entries)
    ids = _metric_ids(entries)
    lines = [
        "# Evaluation dashboard",
        "",
        "Cells show the value; `met` / `unmet` is against the metric's target, `n/a` means the "
        "evaluation could not compute it and `pending` that no engine ran. Replayed runs measure "
        "recorded data, not a live system.",
        "",
        "## Matrix (latest version of each challenge)",
        "",
        "| Challenge | Version | " + " | ".join(ids) + " |",
        "|---|---|" + "---|" * len(ids),
    ]
    for entry in latest.values():
        by_id = {o.result.metric_id.value: o for o in entry.report.outcomes}
        cells = [f"{_short(by_id[m])} ({_state(by_id[m])})" if m in by_id else "-" for m in ids]
        lines.append(f"| {_title(entry)} | {entry.version} | " + " | ".join(cells) + " |")
    lines += [
        "",
        "## Versions",
        "",
        "| Challenge | Version | Mode | Matrix points | Research quality | Complete | Computed |",
        "|---|---|---|---|---|---|---|",
    ]
    for entry in sorted(
        entries, key=lambda e: (e.challenge is None, e.challenge or 0, _version_key(e.version))
    ):
        points, quality, complete = _points(entry.report)
        counts = entry.report.counts()
        lines.append(
            f"| {_title(entry)} | {entry.version} | {entry.report.run.mode or '-'} | {points} | "
            f"{quality} | {complete} | {counts['computed']}/{sum(counts.values())} |"
        )
    lines += ["", "## Benchmark", "", "| Challenge | Version | Gold comparison |", "|---|---|---|"]
    lines += [
        f"| {_title(e)} | {e.version} | {cell(_bench_state(e), 90)} |" for e in latest.values()
    ]
    return "\n".join(lines) + "\n"


_CSS = """
:root{--bg:#fff;--fg:#1c1f23;--muted:#5d6670;--line:#d9dde2;--met:#d8f0df;--unmet:#f8d9d6;
--na:#ececec;--info:#e3ecfa;--pending:#fbefc9}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]){--bg:#15181c;--fg:#e6e8eb;
--muted:#9aa4af;--line:#323941;--met:#1f4a2e;--unmet:#5a2723;--na:#2a2e33;--info:#243651;
--pending:#53461a}}
:root[data-theme="dark"]{--bg:#15181c;--fg:#e6e8eb;--muted:#9aa4af;--line:#323941;--met:#1f4a2e;
--unmet:#5a2723;--na:#2a2e33;--info:#243651;--pending:#53461a}
body{background:var(--bg);color:var(--fg);font:15px/1.5 system-ui,sans-serif;margin:0;
padding:24px 16px}
main{max-width:1200px;margin:0 auto}h1{font-size:1.5rem}h2{font-size:1.1rem;margin-top:2rem}
p{color:var(--muted)}.wrap{overflow-x:auto}table{border-collapse:collapse;width:100%}
th,td{border:1px solid var(--line);padding:4px 8px;text-align:left;white-space:nowrap}
td.met{background:var(--met)}td.unmet{background:var(--unmet)}td.na{background:var(--na)}
td.info{background:var(--info)}td.pending{background:var(--pending)}
"""


def render_html(entries: list[DashboardEntry]) -> str:
    """Return the dashboard as one self-contained HTML page."""
    esc = html.escape
    latest = latest_per_challenge(entries)
    ids = _metric_ids(entries)
    body: list[str] = []
    if not entries:
        body.append("<p>No evaluated run was found.</p>")
    else:
        head = "".join(f"<th>{esc(m)}</th>" for m in ids)
        rows = []
        for entry in latest.values():
            by_id = {o.result.metric_id.value: o for o in entry.report.outcomes}
            tds = "".join(
                f'<td class="{_state(by_id[m])}" title="{esc(by_id[m].name)}">'
                f"{esc(_short(by_id[m]))}</td>"
                if m in by_id
                else "<td>-</td>"
                for m in ids
            )
            rows.append(f"<tr><td>{esc(_title(entry))}</td><td>{esc(entry.version)}</td>{tds}</tr>")
        body.append(
            '<h2>Matrix (latest version of each challenge)</h2><div class="wrap"><table>'
            f"<tr><th>Challenge</th><th>Version</th>{head}</tr>{''.join(rows)}</table></div>"
        )
        vrows = []
        for entry in sorted(
            entries, key=lambda e: (e.challenge is None, e.challenge or 0, _version_key(e.version))
        ):
            points, quality, complete = _points(entry.report)
            counts = entry.report.counts()
            vrows.append(
                f"<tr><td>{esc(_title(entry))}</td><td>{esc(entry.version)}</td>"
                f"<td>{esc(entry.report.run.mode or '-')}</td><td>{esc(points)}</td>"
                f"<td>{esc(quality)}</td><td>{esc(complete)}</td>"
                f"<td>{counts['computed']}/{sum(counts.values())}</td></tr>"
            )
        body.append(
            '<h2>Versions</h2><div class="wrap"><table><tr><th>Challenge</th><th>Version</th>'
            "<th>Mode</th><th>Matrix points</th><th>Research quality</th><th>Complete</th>"
            f"<th>Computed</th></tr>{''.join(vrows)}</table></div>"
        )
        brows = "".join(
            f"<tr><td>{esc(_title(e))}</td><td>{esc(e.version)}</td><td>{esc(_bench_state(e))}</td></tr>"
            for e in latest.values()
        )
        body.append(
            '<h2>Benchmark</h2><div class="wrap"><table><tr><th>Challenge</th><th>Version</th>'
            f"<th>Gold comparison</th></tr>{brows}</table></div>"
        )
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f"<title>Evaluation dashboard</title><style>{_CSS}</style></head><body><main>"
        "<h1>Evaluation dashboard</h1><p>Cells show the value, coloured by whether the target is "
        "met, unmet, not applicable (grey), informational or pending. Replayed runs measure "
        "recorded data, not a live system.</p>" + "".join(body) + "</main></body></html>"
    )


def write_dashboard(entries: list[DashboardEntry], out_dir: Path) -> tuple[Path, Path]:
    """Write ``dashboard.md`` and ``dashboard.html`` into ``out_dir``; return their paths."""
    out_dir.mkdir(parents=True, exist_ok=True)
    md, page = out_dir / "dashboard.md", out_dir / "dashboard.html"
    md.write_text(render_markdown(entries), encoding="utf-8")
    page.write_text(render_html(entries), encoding="utf-8")
    return md, page
