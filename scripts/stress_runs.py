"""Run research tasks together under the scheduler and check that they stayed apart (P50).

The library behind ``tests/stress`` and ``scripts/run_stress.py``. Every run is a real
offline-replay run of the whole graph (recorded HTTP, no key, no memory), started through
:class:`RunScheduler` under one shared HTTP patch with a private recording pool per run
(``replay_farm``). Nothing here fabricates a result: an outcome records what the run produced,
how long it took, and the error it ended with if it ended in a typed one. Any other exception
is a crash and propagates.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import shutil
import time
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from agent.run_queue import RunScheduler
from ara.config import Settings, project_root
from ara.errors import AraError
from graph.runtime import RunOptions
from scripts.offline_replay import replay_farm
from scripts.research_run import RunResult, run_research

__all__ = [
    "BatchRun",
    "RunOutcome",
    "config_with_fmp_limit",
    "isolation_findings",
    "run_batch",
    "summarise",
]

_IDS = re.compile(r"\b(?:ses|tr|sp|rep)_[0-9a-f]+\b")
_OWN_TOKENS = re.compile(r"\b(ses_[0-9a-f]+|tr_[0-9a-f]+)\b")


@dataclass(frozen=True, slots=True)
class BatchRun:
    """One request in a batch."""

    label: str
    query: str
    options: RunOptions
    settings: Settings | None = None


@dataclass(slots=True)
class RunOutcome:
    """What one request ended as."""

    run: BatchRun
    out_dir: Path
    seconds: float
    result: RunResult | None = None
    error: AraError | None = None
    trace_ids: set[str] = field(default_factory=set)

    @property
    def report_markdown(self) -> str:
        """The final report's Markdown, or empty when the run ended without one."""
        report = self.result.state["final_report"] if self.result else None
        return (report.markdown or "") if report else ""


async def run_batch(
    runs: Sequence[BatchRun], root: Path, *, scheduler: RunScheduler | None = None
) -> list[RunOutcome]:
    """Start every run at once through ``scheduler`` and wait for all of them.

    A run that ends in a typed :class:`~ara.errors.AraError` (a refused or timed-out admission, a
    configuration problem) is recorded in its outcome; anything else is a crash and raises.
    """
    sched = scheduler or RunScheduler()

    async def one(run: BatchRun) -> RunOutcome:
        out = root / run.label
        started = time.monotonic()
        try:
            result = await sched.run(
                lambda: run_research(
                    run.query,
                    options=run.options,
                    output_dir=out,
                    use_memory=False,
                    settings=run.settings,
                ),
                urgency=run.options.urgency,
            )
        except AraError as exc:
            return RunOutcome(run, out, time.monotonic() - started, error=exc)
        outcome = RunOutcome(run, out, time.monotonic() - started, result=result)
        outcome.trace_ids = _trace_ids(out / "trace.jsonl")
        return outcome

    with replay_farm():
        return list(await asyncio.gather(*(one(r) for r in runs)))


def _trace_ids(path: Path) -> set[str]:
    if not path.exists():
        return set()
    ids: set[str] = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            ids.add(str(json.loads(line).get("trace_id")))
    return ids


def digest(markdown: str) -> str:
    """A hash of a report with every generated id removed, to compare runs of one request."""
    return hashlib.sha256(_IDS.sub("", markdown).encode()).hexdigest()[:12]


def isolation_findings(outcomes: Sequence[RunOutcome]) -> list[str]:
    """Return what crossed between runs; an empty list means they stayed apart."""
    found: list[str] = []
    done = [o for o in outcomes if o.result is not None]
    sessions = Counter(o.result.session_id for o in done if o.result)
    found += [f"session id {s} used by {n} runs" for s, n in sessions.items() if n > 1]
    for o in done:
        if o.result is None:
            continue
        label, state = o.run.label, o.result.state
        if len(o.trace_ids) != 1 or state.get("trace_id") not in o.trace_ids:
            found.append(f"{label}: trace file holds trace ids {sorted(o.trace_ids)}")
        if state.get("query_raw") != o.run.query:
            found.append(f"{label}: state holds another run's query")
        own = {o.result.session_id, *o.trace_ids}
        log = (o.out_dir / "run.log").read_text(encoding="utf-8")
        foreign = set(_OWN_TOKENS.findall(log)) - own
        if foreign:
            found.append(f"{label}: run.log mentions other runs' ids {sorted(foreign)}")
    traces = Counter(t for o in done for t in o.trace_ids)
    found += [f"trace id {t} appears in {n} runs" for t, n in traces.items() if n > 1]
    same: dict[tuple[str, str], set[str]] = {}
    for o in done:
        same.setdefault((o.run.query, repr(o.run.options)), set()).add(digest(o.report_markdown))
    found += [
        f"identical requests produced {len(d)} different reports"
        for d in same.values()
        if len(d) > 1
    ]
    return found


def summarise(outcomes: Sequence[RunOutcome]) -> list[dict[str, object]]:
    """One row per run for the stress report: measured, never estimated."""
    rows: list[dict[str, object]] = []
    for o in outcomes:
        row: dict[str, object] = {"label": o.run.label, "seconds": round(o.seconds, 1)}
        if o.result is None:
            row |= {"ended": type(o.error).__name__, "detail": str(o.error)[:160]}
        else:
            state = o.result.state
            calls = list(state.get("tool_calls") or [])
            errors = list(state.get("errors") or [])
            row |= {
                "ended": "report",
                "words": len(o.report_markdown.split()),
                "tool_calls": len(calls),
                "ok_calls": sum(1 for c in calls if c.result.succeeded),
                "errors": len(errors),
                "recovered": sum(1 for e in errors if e.recovered),
                "gap_sections": len(getattr(state.get("degradation"), "gap_sections", ()) or ()),
                "replay_misses": len(o.result.replay_misses),
                "report_digest": digest(o.report_markdown),
            }
        rows.append(row)
    return rows


def config_with_fmp_limit(tmp: Path, limit: int) -> Path:
    """Copy ``config/`` under ``tmp`` with FMP's daily request allowance set to ``limit``."""
    config = tmp / "config"
    shutil.copytree(project_root() / "config", config)
    budgets = config / "budgets.yaml"
    text = budgets.read_text(encoding="utf-8")
    old = "  fmp:\n    requests_per_day: 250"
    if text.count(old) != 1:
        raise ValueError("config/budgets.yaml no longer has the fmp allowance this helper edits")
    budgets.write_text(text.replace(old, f"  fmp:\n    requests_per_day: {limit}"), "utf-8")
    return config
